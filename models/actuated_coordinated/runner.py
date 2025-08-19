import sys
import struct
import time
import re
import pandas as pd
import numpy as np
import traci
from sumolib import checkBinary
import sumolib
import optparse
import traci.constants as tc
from networkdata import NetworkData


# parameters
SIM_LENGTH = 36000 # 0.1 seconds per step
WARMUP = 100
RED = [255, 0, 0,]
GREEN = [0, 255, 0]


def main():
    """execute TraCI control loop"""    

    # dic of intersection and radius to subscribe veh information
    ints_subscription_radius = {
        'barton': 200,
        'murffin': 200,
        'traverWood': 200,
        'nixon': 200,
        'huron': 200,
        'green': 200,
        '23RampW': 200,
        '23RampE': 200,
        'earhart': 200,
        'whitehall': 200,
        'dixboro': 200,
    }
    
    # data structures to store both vehicle and traffic lights data (list of dic)
    veh_x_pos_east = []
    veh_x_pos_west = []
    traffic_lights_east = []
    traffic_lights_west = []
    traffic_lights_x_pos = []
    
    # desired lanes to get information from (principal corridor edges ids)
    # ------------- uncomment lines for preferred bounds ---------------------
    # eastbound direction
    east_bound_edges = [f"p{i}" for i in range(1, 36)]
    east_bound_edges.append("p4-5")
    
    # westbound direction
    west_bound_edges = [f"-p{i}" for i in range(1, 36)]
    west_bound_edges.append("-p25*")
    west_bound_edges.append("-p4-5")
    # west_bound_left_turns.append("8#2") # right turn before 23RampE also give noise
    # ------------------------------------------------------------------------

    # call for simulation start
    start_simulation()
    
    # get intersections nodes outgoind edges
    turn_edges = {}
    net = NetworkData('./data/plymouth.net.xml')
    node_data, intersection_data = net.get_node_data(net.net)
    
    for intersection in intersection_data:
        turn_edges[intersection] = list(intersection_data[intersection]['outgoing'])
    
    # delete outgoind node edges that belon to the principal corridor
    for edges in turn_edges.values():
        for edge in edges.copy(): # iterates over a copy to avoid problems
            if edge in east_bound_edges or edge in west_bound_edges:
                edges.remove(edge)

    # get traffic lights IDs
    traffic_light_ids = traci.trafficlight.getIDList()
    
    # get traffic lights positions
    for junction in traffic_light_ids:
        x_pos = traci.junction.getPosition(junction)[0]
        tls_pos_info = {
            'id': junction,
            'x_pos': x_pos,
        } 
        
        traffic_lights_x_pos.append(tls_pos_info)
        
    # save traffic lights position to CSV (same for both EB and WB)
    df_tls_pos = pd.DataFrame(traffic_lights_x_pos)
    df_tls_pos.to_csv('./out/traffic_lights_position.csv')
        
    # loops over intersection an set intersection subscription
    for int in ints_subscription_radius:
        subscribe_intersection(int, ints_subscription_radius[int])
        
    # dic of dics: stores the time t when the vehicle v arrives at lane l
    t_0 = {key: {} for key in ints_subscription_radius}

    # dic of dics: travel delay per vehicle at intersection i
    d_i = {key: 0 for key in ints_subscription_radius}

    # get starting time
    start_time = time.time()
    
    # loops over simulation steps
    step = 0
    while step < SIM_LENGTH:
        # run simulation step
        traci.simulationStep()
        time_step = traci.simulation.getTime()
        print(time_step)
        
        # --------------------------------- AVERAGE VEHICLE DELAY LOGIC --------------------------------------
        # iterates over network intersections
        for intersection in ints_subscription_radius:
            current_surrounding_vehicles = (
                traci
                .junction
                .getContextSubscriptionResults(intersection)
                )
            
            # if not vehicle in intersection radius, move to next intersection
            if not current_surrounding_vehicles:
                continue
            
            # cumulative travel delay of all vehicles in all incoming lanes at intersection i at time t
            d_i_t = 0

            # number of vehicles at time t
            vehicles_count = len(current_surrounding_vehicles)
            
            for veh in current_surrounding_vehicles:
                # check if vehicle arrival time is already tracked
                if veh not in t_0[intersection]:
                    t_0[intersection][veh] = time_step
                    
                # get next tls info
                next_tls_info = traci.vehicle.getNextTLS(veh) # set of sets with ((tlsID, tlsIndex, distance, state),...)
                
                # if vehicle not in upstream or not intersection ahead, move to next
                if not next_tls_info or next_tls_info[0][0] != intersection:
                    continue
                    
                # calculate the expected min travel time -> time = distance / speed
                distance_to_intersection = traci.vehicle.getNextTLS(veh)[0][2]
                max_speed = current_surrounding_vehicles[veh][tc.VAR_ALLOWED_SPEED]
                t_min = distance_to_intersection / max_speed 
                
                # calculate vehicle travel delay
                d = time_step - t_0[intersection][veh] - t_min
                
                # add vehicle travel delay to cumulative travel delay of all vehicles v of all lanes of intersection at time t
                d_i_t += d
            
            # append to travel delay per vehicle at intersection i d_i
            # (cumulative travel delay) / (number of vehicles)
            d_i[intersection] += d_i_t / vehicles_count
        # ----------------------------------------------------------------------------------------------------
        
        # ------------------------- TRAJECTORIES ANALYSIS ----------------------------------------------------
        # # get vehicles data
        # # east bound
        # veh_step = get_veh_pos_step(desired_edges=east_bound_edges, turn_edges=turn_edges)
        # if veh_step:
        #     veh_x_pos_east.append(veh_step)
        # # west bound
        # veh_step = get_veh_pos_step(desired_edges=west_bound_edges, turn_edges=turn_edges)
        # if veh_step:
        #     veh_x_pos_west.append(veh_step)

        # # get traffic lights data
        # # east bound
        # traffic_lights_step = get_tls_info_step(traffic_light_ids, desired_edges=east_bound_edges, bound="east")
        # traffic_lights_east.append(traffic_lights_step)
        # # west bound
        # traffic_lights_step = get_tls_info_step(traffic_light_ids, desired_edges=west_bound_edges, bound="west")
        # traffic_lights_west.append(traffic_lights_step)
        # ----------------------------------------------------------------------------------------------------
        step += 1
        
    print(":) SIMULATION RAN SUCCESSFULLY :)")
    print(f'Simulation execution time: {time.time() - start_time}')
    print("Processing data..................")
    
    # ------------------------------- PROCESS AVERAGE VEHICLE DELAY DATA -------------------------------------
    # calculate average  delay per vehicle at each intersection
    d_i_bar = {key: value / SIM_LENGTH for key, value in d_i.items()}
    # save info
    df = pd.DataFrame(list(d_i_bar.items()), columns=['intersection', 'd_i_bar'])
    df.to_csv('./out/average_delay.csv')
    # --------------------------------------------------------------------------------------------------------
    
    # ------------------------------- PROCESS AND SAVE TRAJECTORIES DATA -------------------------------------
    # # # save vehicles data
    # save_step_info(veh_x_pos_east, path='./out/vehicle_positions_east.csv')
    # save_step_info(veh_x_pos_west, path='./out/vehicle_positions_west.csv')
    # # save traffic lights data
    # save_step_info(traffic_lights_east, path='./out/traffic_lights_state_east.csv')
    # save_step_info(traffic_lights_west, path='./out/traffic_lights_state_west.csv')
    # --------------------------------------------------------------------------------------------------------
    
    print(f'Total execution time: {time.time() - start_time}')
    # close simulation
    traci.close()
    sys.stdout.flush()


def get_options():
    """
    Parse command-line options for the SUMO simulation tool.

    Returns:
        options: A namespace containing the parsed options.
        
    The function creates an OptionParser instance to parse command-line 
    arguments for SUMO. It adds an option '--nogui' to specify running 
    the command-line version. The default value for '--nogui' is False.
    """
    optParser = optparse.OptionParser()
    optParser.add_option(
        "--nogui", action="store_true",
        default=False, help="run the commandline version of sumo",)
    options, args = optParser.parse_args()

    return options


def start_simulation():
    """Start the simulation"""
    options = get_options()

    if options.nogui:
        sumoBinary = checkBinary('sumo')
    else:
        sumoBinary = checkBinary('sumo-gui')

    traci.start(
        [
            sumoBinary,
            "-c",
            "data/plymouth.sumocfg",
        ]
    )


def change_veh_color():
    # get ids and speed of the vehicles running in the simulation
    vehicles_data = [
        (veh_id, traci.vehicle.getSpeed(veh_id))
        for veh_id in traci.vehicle.getIDList()
        ]
    # iterates over vehicles in the network
    for id, speed in vehicles_data:
        # if vehicle is stop change color to red
        if speed < 0.1:
            traci.vehicle.setColor(id, RED)
        else:
            traci.vehicle.setColor(id, GREEN)
            

def get_delay(intersections):
    # TO DO: implement the delay equation into a function
    pass
    
    
def get_veh_pos_step(desired_edges, turn_edges):
    """
    Retrieves the x position of vehicles on specified roads in a simulation
    step. Using TraCI gets the current position of a vehicle in the 
    simulation and returns a list of dics containing vehicles id and 
    x-position, provided that these vehicles are on the specific roads in 
    'desired edges'.

    Args:
        desired_edges (list of str): A list of road (edge) IDs where vehicle 
                                     information is desired.

    Returns:
        list of dict
    """    
    # list of dic to store vehicles's step data {id: , x_pos:}
    veh_step = []

    # get current vehicles IDs in simulation
    veh_ids = traci.vehicle.getIDList()
    
    # loops over current vehicles
    for veh in veh_ids:
        # check if vehicle in principal road and not turning in next intersection and not turning before 23 ramp west
        if traci.vehicle.getRoadID(veh) in desired_edges and not is_vehicle_turning(veh, turn_edges) and traci.vehicle.getRoute(veh)[-1] != '8#2':
            # if so track vehicle id and position
            veh_info = {
                'id': veh, 
                'x_pos': traci.vehicle.getPosition(veh)[0],                    
            }
            # append vehicle info to current step
            veh_step.append(veh_info)
        else:
            pass
    
    return veh_step


def is_vehicle_turning(veh, turn_edges):
    """check if the vehicle is turning in the next intersection
    
    Args:
        veh (_type_): _description_
    """
    try:
        # get vehicle route
        route = traci.vehicle.getRoute(veh)
        # get next tls intersection
        next_intersection = traci.vehicle.getNextTLS(veh)[0][0] # set of sets with ((tlsID, tlsIndex, distance, state),...)
        # gets next tls turn edges
        next_tls_turn_edges = turn_edges[next_intersection]
        # checks if the vehicle is turning on next intersection
        for turn in next_tls_turn_edges:
            if turn in route:
                return True
        return False

    # if no next intersection ahead
    except IndexError:
        # is also the vehicle not turning
        return False
    

def get_tls_info_step(traffic_light_ids, desired_edges, bound):
    """
    Retrieves the traffic light states for specified traffic lights and edges
    in a simulation step.

    This function uses TraCI to get the current state of traffic lights controlling
    the specified edges and returns a list of dictionaries containing traffic light 
    IDs and their corresponding light states.

    Args:
        traffic_light_ids (list of str): A list of traffic light IDs for which information 
                                         is desired.
        desired_edges (list of str): A list of edge IDs that are of interest for the 
                                     traffic light states.

    Returns:
        list of dict: A list of dictionaries.
    """
    # List of dictionaries to store traffic lights' step data
    tls_step = []

    # Loop through each traffic light ID
    for tls_id in traffic_light_ids:
        # Get the controlled links for the current traffic light
        controlled_links = traci.trafficlight.getControlledLinks(tls_id)
        positions = []

        # Iterate over controlled movements in the traffic light program
        for links in controlled_links:
            # Controlled movements have the same program for edges
            if len(links) == 1:
                # Iterate over edge connections in controlled movements
                for edge in links:
                    # Append desired edge connection traffic light state (r, y, G)
                    if (analyze_text(edge[0], bound) in desired_edges) and (analyze_text(edge[1], bound) in desired_edges):
                        positions.append(controlled_links.index(links))
                        
            elif len(links) > 1:
                # Controlled movements have different programs for edges
                edge_list = []
                # Iterate over edge connections in controlled movements
                for edge in links:
                    if (analyze_text(edge[0], bound) in desired_edges) and (analyze_text(edge[1], bound) in desired_edges):
                        edge_list.append(edge)
                
                # Check if edge_list has been rewritten
                if edge_list:
                    positions.append(controlled_links.index(links))
                    edge_list = []

        # Concatenate the states of the traffic lights at the desired positions
        state = "".join(
            traci
            .trafficlight.getRedYellowGreenState(tls_id)[pos] for pos in positions
        )
        
        # Create a dictionary with the traffic light ID and its state
        tls_info = {
            'id': tls_id,
            'state': state,
        }
        
        # Append traffic light info to the current step
        tls_step.append(tls_info)
    
    return tls_step


def save_step_info(data_to_process, path):  
    """
    Convert a list of dictionaries containing step-by-step data into a 
    structured Pandas DataFrame and save it as a CSV file.

    This function takes a list of dictionaries where each dictionary 
    represents data at a simulation step. It structures this data into a 
    Pandas DataFrame, pivoting the DataFrame so that each vehicle ID becomes
    a column and each step becomes a row. The DataFrame is then saved to a 
    CSV file at the specified path.

    Args:
    data_to_process : list of list of dict
        The data to be processed, where each outer list element corresponds to 
        a simulation step. Each inner list contains dictionaries with data 
        entries for that step, typically representing vehicle information. 
        Each dictionary should have the same structure and keys.
        
    path : str
        The file path where the resulting CSV file will be saved.
    """
    column_names = list(data_to_process[0][0].keys())
    
    # flatten the list of dictionaries to prepare for DataFrame creation
    flat_data = [
        {'step': step, column_names[0]: item[column_names[0]], column_names[1]: item[column_names[1]]}
        for step, step_data in enumerate(data_to_process)
        for item in step_data
    ]

    # convert list of dictionaries to DataFrame
    df = pd.DataFrame(flat_data)

    # pivot the DataFrame to have vehicle IDs as columns and steps as rows
    pivot_df = df.pivot(index='step', columns=column_names[0], values=column_names[1])

    # save traffic lights state DataFrame to CSV
    pivot_df.to_csv(path, index=True)


def analyze_text(text, bound):
    if bound == 'east':
        pattern = r"^(p[1-9][0-9]?)"
        
    elif bound == 'west':
        pattern = r"^(-p[1-9][0-9]?)"
    
    regex = re.compile(pattern)
    match = regex.match(text)
    if match:
        return match.group(1)
    

def subscribe_intersection(intersection: str, distance: int):
    """
    Subscribes to the context of a given intersection to monitor vehicles 
    within a specified distance.

    This function sets up a context subscription for a junction in a SUMO 
    simulation. It allows monitoring of vehicles within a specified radius 
    around the intersection, subscribing to vehicle variables. Specifically, 
    this function subscribes to the `VAR_ALLOWED_SPEED` of vehicles within 
    the given distance.

    Args:
    intersection : str
        The ID of the intersection (junction) to subscribe to. This should 
        match the ID used in the SUMO network definition.
        
    distance : int
        The radius (in meters) around the intersection within which to monitor
        vehicles.
    """
    traci.junction.subscribeContext(
        intersection,
        tc.CMD_GET_VEHICLE_VARIABLE,
        distance,
        [tc.VAR_ALLOWED_SPEED,],
    )


if __name__ == "__main__":
    main()
